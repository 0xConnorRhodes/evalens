import math

CC_UNITS = {
    "CC700-16TB": {"capacity": 50, "price": 8499},
    "CC500-8TB": {"capacity": 25, "price": 5499},
    "CC300-4TB": {"capacity": 10, "price": 2999},
}

SKUS = list(CC_UNITS.keys())


def _cheapest_combo(needed):
    max_700 = math.ceil(needed / CC_UNITS["CC700-16TB"]["capacity"])
    max_500 = math.ceil(needed / CC_UNITS["CC500-8TB"]["capacity"])

    best_cost = float("inf")
    best_counts = {sku: 0 for sku in SKUS}

    for n700 in range(max_700 + 1):
        cap_700 = n700 * CC_UNITS["CC700-16TB"]["capacity"]
        if cap_700 >= needed:
            cost = n700 * CC_UNITS["CC700-16TB"]["price"]
            if cost < best_cost:
                best_cost = cost
                best_counts = {"CC700-16TB": n700, "CC500-8TB": 0, "CC300-4TB": 0}
            continue
        remaining_after_700 = needed - cap_700
        max_500_for_700 = math.ceil(
            remaining_after_700 / CC_UNITS["CC500-8TB"]["capacity"]
        )
        for n500 in range(max_500_for_700 + 1):
            cap_500 = n500 * CC_UNITS["CC500-8TB"]["capacity"]
            if cap_700 + cap_500 >= needed:
                cost = (
                    n700 * CC_UNITS["CC700-16TB"]["price"]
                    + n500 * CC_UNITS["CC500-8TB"]["price"]
                )
                if cost < best_cost:
                    best_cost = cost
                    best_counts = {
                        "CC700-16TB": n700,
                        "CC500-8TB": n500,
                        "CC300-4TB": 0,
                    }
                continue
            remaining_after_500 = needed - cap_700 - cap_500
            n300 = math.ceil(remaining_after_500 / CC_UNITS["CC300-4TB"]["capacity"])
            cost = (
                n700 * CC_UNITS["CC700-16TB"]["price"]
                + n500 * CC_UNITS["CC500-8TB"]["price"]
                + n300 * CC_UNITS["CC300-4TB"]["price"]
            )
            if cost < best_cost:
                best_cost = cost
                best_counts = {"CC700-16TB": n700, "CC500-8TB": n500, "CC300-4TB": n300}

    return best_counts, best_cost


def calc_cc_summary(rows):
    camera_licenses = sum(r["total_streams"] for r in rows)
    total_stream_units = sum(r["total_streams"] * r["stream_units"] for r in rows)

    counts, _ = _cheapest_combo(total_stream_units)

    total_provisioned = sum(counts[sku] * CC_UNITS[sku]["capacity"] for sku in SKUS)
    leftover = total_provisioned - total_stream_units

    return {
        "camera_licenses": camera_licenses,
        "cc_counts": counts,
        "leftover_stream_units": leftover,
    }
